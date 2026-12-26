import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  ACTIVITY_FRAGMENT_CHAR_LIMIT,
  ACTIVITY_LINE_CHAR_LIMIT,
  activityFragment,
  createActivity,
  formatToolCallLine,
  formatToolResultLine,
} from '../src/activity';
import { loadConfig } from '../src/config';
import type { HarnessMessage, PiHost, ToolResult } from '../src/host';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { sampleCaptureResponse, sampleReady } from './samples';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

function activityAt(env: Record<string, string>, canRenderMessage = true) {
  return createActivity({
    config: loadConfig(env, '/tmp/proj'),
    canRenderMessage,
  });
}

const sampleIndex = {
  tenant_id: 'default',
  project_id: 'proj',
  text: [
    'Mnemora · proyecto proj · 7 vigentes, 1 por revisar',
    '[c1] constraint  No usar MongoDB',
    'Detalle: mnemora_memory get <id>',
  ].join('\n'),
  current_count: 7,
  candidate_count: 1,
  items: [
    {
      ref: 'c1',
      memory_id: 'mem-c1',
      kind: 'constraint',
      content: 'No usar MongoDB',
      valid_from: null,
      scope: 'project',
    },
  ],
};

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

function setupExtension(options: { readonly renderer?: 'none' | 'throw' } = {}) {
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    if (request.url.pathname === '/v1/spend') return jsonResponse({ accepted: 1, duplicates: 0 });
    if (request.url.pathname === '/v1/memory/session-index') return jsonResponse(sampleIndex);
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const base = new FakeHost();
  const host: PiHost =
    options.renderer === undefined
      ? base
      : {
          on: base.on.bind(base),
          registerTool: base.registerTool.bind(base),
          registerCommand: base.registerCommand.bind(base),
          ...(options.renderer === 'throw'
            ? {
                registerMessageRenderer: () => {
                  throw new Error('message renderer unavailable');
                },
              }
            : {}),
        };
  installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-hardening' });
  return { host: base, ctx, time, requests };
}

function resultMessage(results: unknown[]): Record<string, unknown> | undefined {
  for (const result of results) {
    if (typeof result !== 'object' || result === null) continue;
    const message = (result as Record<string, unknown>).message;
    if (typeof message === 'object' && message !== null) {
      return message as Record<string, unknown>;
    }
  }
  return undefined;
}

function deepFreeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const nested of Object.values(value as Record<string, unknown>)) {
      deepFreeze(nested);
    }
  }
  return value;
}

describe('activity hardening (W8b)', () => {
  it('keeps the index renderer fail-open for malformed messages', () => {
    const activity = activityAt({});
    const messageOptions = { expanded: false };
    const render = (message: unknown) =>
      activity.renderIndexMessage(message as HarnessMessage, messageOptions).render(80);

    expect(render(null)).toEqual([]);
    expect(render({ customType: 'mnemora-session-index' })).toEqual([]);
    expect(
      render({ customType: 'mnemora-session-index', content: 42, details: { memories: 1 } }),
    ).toEqual([]);
    expect(
      render({
        customType: 'mnemora-session-index',
        content: 'index',
        get details(): Record<string, unknown> {
          throw new Error('details unavailable');
        },
      }),
    ).toEqual([]);
  });

  it('sanitizes verbose action and details.error into one bounded line', () => {
    const rawAction = 'raw\u001b[31m\nnext\u0007';
    const callLine = formatToolCallLine('custom_tool', { action: rawAction }, 'verbose');
    expect(callLine).toBe('Mnemora · raw next?');
    expect(callLine).not.toContain('\u001b');
    expect(callLine).not.toContain('\n');
    expect(callLine?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);

    const longCallLine = formatToolCallLine(
      'custom_tool',
      { action: `start\u001b[31m\n${'x'.repeat(500)}` },
      'verbose',
    );
    expect(longCallLine).not.toBeNull();
    expect(longCallLine).not.toContain('\u001b');
    expect(longCallLine).not.toContain('\n');
    expect(longCallLine?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);

    const result = formatToolResultLine(
      'mnemora_memory',
      {
        content: [{ type: 'text', text: 'failed' }],
        details: { action: 'search', error: 'bad\u001b[31m\nkind\u0007' },
      },
      { action: 'search' },
    );
    expect(result).toBe('memoria · error · bad kind?');
    expect(result).not.toContain('\u001b');
    expect(result).not.toContain('\n');
    expect(result?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);

    const longResult = formatToolResultLine(
      'mnemora_memory',
      {
        content: [{ type: 'text', text: 'failed' }],
        details: { action: 'search', error: `bad\u001b[31m\n${'e'.repeat(500)}` },
      },
      { action: 'search' },
    );
    expect(longResult).not.toBeNull();
    expect(longResult).not.toContain('\u001b');
    expect(longResult).not.toContain('\n');
    expect(longResult?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
  });

  it('rejects inherited property names as risk labels', () => {
    expect(
      formatToolCallLine(
        'mnemora_advisor',
        { action: 'evaluate', impact: 'constructor' },
        'normal',
      ),
    ).toBe('Advisor');
    expect(
      formatToolResultLine(
        'mnemora_advisor',
        { content: [{ type: 'text', text: 'x' }], details: { action: 'evaluate' } },
        { action: 'evaluate', impact: 'constructor' },
      ),
    ).toBe('Advisor · evaluación');
  });

  it('does not read result content in quiet mode', () => {
    let reads = 0;
    const result = {
      get content(): readonly { type: 'text'; text: string }[] {
        reads += 1;
        throw new Error('content must not be read in quiet mode');
      },
      details: { action: 'search', count: 2 },
    } as unknown as ToolResult;
    expect(
      formatToolResultLine('mnemora_memory', result, { action: 'search' }, 'quiet'),
    ).toBeNull();
    expect(reads).toBe(0);

    const evaluateResult = {
      get content(): readonly { type: 'text'; text: string }[] {
        reads += 1;
        throw new Error('content must not be read in quiet mode');
      },
      details: { action: 'evaluate' },
    } as unknown as ToolResult;
    expect(
      formatToolResultLine(
        'mnemora_advisor',
        evaluateResult,
        { action: 'evaluate', impact: 'MEDIUM' },
        'quiet',
      ),
    ).toBe('Advisor · riesgo medio');
    expect(reads).toBe(0);
  });
});

describe('activity durable probes (W8b)', () => {
  it('redacts a plain secret, a PEM block and the configured token before clipping at 60', () => {
    const plainSecret = 'sk-abcdefghijklmnopqrstuvwx';
    const plainFragment = activityFragment(`${'p'.repeat(45)} ${plainSecret}`);
    expect(plainFragment.length).toBeLessThanOrEqual(ACTIVITY_FRAGMENT_CHAR_LIMIT);
    expect(plainFragment).toBe(`${'p'.repeat(45)} [REDACTED]`);
    expect(plainFragment).not.toContain('sk-');

    const pem = ['-----BEGIN PRIVATE KEY-----', 'B'.repeat(24), '-----END PRIVATE KEY-----'].join(
      '\n',
    );
    const pemFragment = activityFragment(`${'k'.repeat(40)} ${pem}`);
    expect(pemFragment.length).toBeLessThanOrEqual(ACTIVITY_FRAGMENT_CHAR_LIMIT);
    expect(pemFragment).toBe(`${'k'.repeat(40)} [REDACTED]`);
    expect(pemFragment).not.toContain('BEGIN');
    expect(pemFragment).not.toContain('B'.repeat(8));

    const token = 'token-value-0123456789abcdef';
    const activity = activityAt({ MNEMORA_API_TOKEN: token });
    const line = activity.saveNotification({
      kind: 'convention',
      state: 'CANDIDATE',
      id: 'mem-1',
      content: `${'t'.repeat(45)} ${token}`,
    });
    expect(line).not.toBeNull();
    const fragment = line?.split('«')[1]?.split('»')[0] ?? '';
    expect(fragment.length).toBeLessThanOrEqual(ACTIVITY_FRAGMENT_CHAR_LIMIT);
    expect(fragment).toBe(`${'t'.repeat(45)} [REDACTED]`);
    expect(fragment).not.toContain(token.slice(0, 12));
  });

  it('keeps off and quiet levels silent except for quiet errors and decisions', () => {
    const args = { action: 'search', query: 'note' };
    const result: ToolResult = {
      content: [{ type: 'text', text: 'x' }],
      details: { action: 'search', count: 1 },
    };
    const errorResult: ToolResult = {
      content: [{ type: 'text', text: 'failed' }],
      details: { action: 'search', error: 'invalid' },
      isError: true,
    };
    const advisorResult: ToolResult = {
      content: [{ type: 'text', text: 'verdict' }],
      details: { action: 'evaluate' },
    };
    const message = {
      customType: 'mnemora-session-index',
      content: 'index',
      details: { memories: 2, candidates: 1, tokens: 8 },
    };
    const options = { expanded: false, isPartial: false };
    const context = { args };

    for (const level of ['off', 'quiet'] as const) {
      const activity = activityAt({ MNEMORA_ACTIVITY: level });
      expect(activity.indexVisible(), level).toBe(false);
      expect(activity.signalVisible(), level).toBe(false);
      expect(
        activity.saveNotification({
          kind: 'convention',
          state: 'CANDIDATE',
          id: 'mem-1',
          content: 'saved text',
        }),
        level,
      ).toBeNull();
      expect(activity.freshnessLine('SYNCED', 2), level).toBeNull();
      expect(activity.renderIndexMessage(message, { expanded: false }).render(80), level).toEqual(
        [],
      );
      expect(activity.renderToolCall('mnemora_memory', args).render(80), level).toEqual([]);
      expect(
        activity.renderToolResult('mnemora_memory', result, options, context).render(80),
        level,
      ).toEqual([]);
    }

    const quiet = activityAt({ MNEMORA_ACTIVITY: 'quiet' });
    expect(
      quiet.renderToolResult('mnemora_memory', errorResult, options, context).render(80),
    ).toEqual(['memoria · error · invalid']);
    expect(
      quiet
        .renderToolResult('mnemora_advisor', advisorResult, options, {
          args: { action: 'evaluate', impact: 'MEDIUM' },
        })
        .render(80),
    ).toEqual(['Advisor · riesgo medio']);
    const off = activityAt({ MNEMORA_ACTIVITY: 'off' });
    expect(
      off.renderToolResult('mnemora_memory', errorResult, options, context).render(80),
    ).toEqual([]);
  });

  it('shows no fragment content when the fragment switch is 0', () => {
    const activity = activityAt({ MNEMORA_ACTIVITY_FRAGMENT: '0' });
    const line = activity.saveNotification({
      kind: 'convention',
      state: 'CANDIDATE',
      id: 'mem-1',
      content: 'secret saved text',
    });
    expect(line).toBe('guardado · convención · mem-1');
    expect(line).not.toContain('secret');
  });

  it('keeps renderers pure and fail-open', () => {
    const activity = activityAt({});
    const args = { action: 'search', query: 'note' };
    const result: ToolResult = {
      content: [{ type: 'text', text: 'result text' }],
      details: { action: 'search', count: 1 },
    };
    const message = {
      customType: 'mnemora-session-index',
      content: 'index body',
      details: { memories: 2, candidates: 1, tokens: 8 },
    };
    const argsBefore = structuredClone(args);
    const resultBefore = structuredClone(result);
    const messageBefore = structuredClone(message);
    deepFreeze(args);
    deepFreeze(result);
    deepFreeze(message);

    const callLines = activity.renderToolCall('mnemora_memory', args).render(80);
    expect(callLines).toEqual(['búsqueda · «note»']);
    expect(
      activity
        .renderToolResult('mnemora_memory', result, { expanded: false, isPartial: false }, { args })
        .render(80),
    ).toHaveLength(1);
    const indexLines = activity.renderIndexMessage(message, { expanded: false }).render(80);
    expect(indexLines).toEqual(['índice inyectado · 2 memorias · ~8 tokens (estimado)']);
    expect(args).toEqual(argsBefore);
    expect(result).toEqual(resultBefore);
    expect(message).toEqual(messageBefore);

    const throwingArgs = {
      get action(): string {
        throw new Error('action unavailable');
      },
    };
    expect(() => activity.renderToolCall('mnemora_memory', throwingArgs)).not.toThrow();
    expect(activity.renderToolCall('mnemora_memory', throwingArgs).render(80)).toEqual([]);
    const throwingDetails = {
      content: [{ type: 'text', text: 'x' }],
      get details(): Record<string, unknown> {
        throw new Error('details unavailable');
      },
    } as unknown as ToolResult;
    expect(
      activity
        .renderToolResult(
          'mnemora_memory',
          throwingDetails,
          { expanded: false, isPartial: false },
          { args: null },
        )
        .render(80),
    ).toEqual([]);
    const throwingContent = {
      get content(): readonly { type: 'text'; text: string }[] {
        throw new Error('content unavailable');
      },
      details: { action: 'search' },
    } as unknown as ToolResult;
    expect(
      activity
        .renderToolResult(
          'mnemora_memory',
          throwingContent,
          { expanded: false, isPartial: false },
          { args: null },
        )
        .render(80),
    ).toEqual([]);
    expect(
      activity
        .renderToolResult(
          'mnemora_memory',
          null as unknown as ToolResult,
          { expanded: false, isPartial: false },
          { args: null },
        )
        .render(80),
    ).toEqual([]);
    expect(
      activity.saveNotification({
        kind: 'convention',
        state: 'CANDIDATE',
        id: 'mem-1',
        get content(): string {
          throw new Error('content unavailable');
        },
      }),
    ).toBeNull();
  });

  it('keeps index bytes unchanged and adds zero spend ledger entries from rendering', async () => {
    const enabled = setupExtension();
    await enabled.host.emit('session_start', { reason: 'startup' }, enabled.ctx);
    const enabledMessage = resultMessage(
      await enabled.host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: 'hola' },
        enabled.ctx,
      ),
    );
    expect(enabledMessage?.display).toBe(true);
    const content = String(enabledMessage?.content ?? '');
    expect(content).not.toBe('');
    await enabled.time.flush();
    const spendEntries = () =>
      enabled.requests
        .filter((request) => request.url.pathname === '/v1/spend')
        .flatMap(
          (request) =>
            (JSON.parse(request.body ?? '{}') as { entries?: Record<string, unknown>[] }).entries ??
            [],
        );
    const beforeRendering = spendEntries();
    expect(beforeRendering).toHaveLength(1);
    expect(beforeRendering[0]?.characters).toBe(content.length);

    const renderer = enabled.host.messageRenderers.get('mnemora-session-index');
    expect(renderer).toBeDefined();
    expect(
      renderer?.(
        {
          customType: 'mnemora-session-index',
          content,
          details: enabledMessage?.details as Record<string, unknown>,
        },
        { expanded: false },
        {},
      )?.render(80),
    ).toHaveLength(1);
    const tool = enabled.host.tools.find((definition) => definition.name === 'mnemora_memory');
    expect(tool).toBeDefined();
    const toolArgs = { action: 'search', query: 'note' };
    expect(tool?.renderCall?.(toolArgs, {}, { args: toolArgs })?.render(80)).toHaveLength(1);
    expect(
      tool
        ?.renderResult?.(
          { content: [{ type: 'text', text: 'result' }], details: { action: 'search', count: 1 } },
          { expanded: false, isPartial: false },
          {},
          { args: toolArgs },
        )
        ?.render(80),
    ).toHaveLength(1);
    await enabled.time.flush();
    expect(spendEntries()).toEqual(beforeRendering);

    const hidden = setupExtension({ renderer: 'none' });
    await hidden.host.emit('session_start', { reason: 'startup' }, hidden.ctx);
    const hiddenMessage = resultMessage(
      await hidden.host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: 'hola' },
        hidden.ctx,
      ),
    );
    expect(hiddenMessage?.display).toBe(false);
    expect(hiddenMessage?.content).toBe(content);
    await hidden.time.flush();
  });

  it('keeps the index hidden on a host without a renderer or with a throwing one', async () => {
    const baseline = setupExtension();
    await baseline.host.emit('session_start', { reason: 'startup' }, baseline.ctx);
    const baselineContent = resultMessage(
      await baseline.host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: 'hola' },
        baseline.ctx,
      ),
    )?.content;
    expect(typeof baselineContent).toBe('string');
    await baseline.time.flush();

    for (const renderer of ['none', 'throw'] as const) {
      const { host, ctx, time } = setupExtension({ renderer });
      await host.emit('session_start', { reason: 'startup' }, ctx);
      const message = resultMessage(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'hola' }, ctx),
      );
      expect(message?.display, renderer).toBe(false);
      expect(message?.content, renderer).toBe(baselineContent);
      expect(host.handlerErrors, renderer).toEqual([]);
      expect(host.messageRenderers.size, renderer).toBe(0);
      expect(host.tools.length, renderer).toBeGreaterThan(0);
      await time.flush();
    }
  });
});
