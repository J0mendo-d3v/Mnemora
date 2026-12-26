import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  ACTIVITY_FRAGMENT_CHAR_LIMIT,
  ACTIVITY_LINE_CHAR_LIMIT,
  activityFragment,
  createActivity,
  formatIndexLine,
  formatSaveLine,
  formatToolCallLine,
  formatToolResultLine,
} from '../src/activity';
import { describeConfig, loadConfig } from '../src/config';
import type { ToolRenderContext } from '../src/host';
import { SESSION_INDEX_CUSTOM_TYPE } from '../src/session-index';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { resultText, runTool, setupTools, toolFor } from './support/tool-fixtures';
import { FakePending } from './support/fake-pending';
import { sampleCaptureResponse, sampleReady, sampleTimestamp } from './samples';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

const theme = {
  fg: (_color: string, text: string) => text,
  bold: (text: string) => text,
};

function renderContext(args: unknown): ToolRenderContext {
  return {
    args,
    cwd: '/tmp/proj',
    expanded: false,
    isPartial: false,
    isError: false,
    toolCallId: 'call-1',
    state: {},
  };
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

interface SetupOptions {
  readonly env?: Record<string, string | undefined>;
  readonly ingest?: Record<string, unknown>;
  readonly index?: Record<string, unknown>;
}

function setupExtension(options: SetupOptions = {}) {
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    if (request.url.pathname === '/v1/spend') return jsonResponse({ accepted: 1, duplicates: 0 });
    if (request.url.pathname === '/v1/memory/session-index') {
      return jsonResponse(options.index ?? sampleIndex);
    }
    if (request.url.pathname === '/v1/memory/ingest') {
      return jsonResponse(
        options.ingest ?? {
          memory_id: 'mem-1',
          state: 'CANDIDATE',
          duplicate: false,
          suggested_kind: 'convention',
        },
      );
    }
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const host = new FakeHost();
  installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      ...(options.env ?? {}),
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-activity' });
  return { host, ctx, time, requests };
}

describe('activity configuration', () => {
  it('defaults to normal verbosity with the fragment enabled and exposes it in describeConfig', () => {
    const config = loadConfig({}, '/tmp/proj');
    expect(config.activity).toEqual({ level: 'normal', fragment: true });
    expect(Object.isFrozen(config.activity)).toBe(true);
    const description = describeConfig(config);
    expect(description).toContain('activity: normal');
    expect(description).toContain('activity_fragment: enabled');
  });

  it('parses the verbosity switch and the fragment switch', () => {
    const level = (raw: string) =>
      loadConfig({ MNEMORA_ACTIVITY: raw }, '/tmp/proj').activity.level;
    expect(level('quiet')).toBe('quiet');
    expect(level('verbose')).toBe('verbose');
    expect(level('normal')).toBe('normal');
    expect(level('off')).toBe('off');
    expect(level(' loud ')).toBe('normal');
    expect(level('')).toBe('normal');

    const fragment = (raw: string) =>
      loadConfig({ MNEMORA_ACTIVITY_FRAGMENT: raw }, '/tmp/proj').activity.fragment;
    expect(fragment('0')).toBe(false);
    expect(fragment(' 0 ')).toBe(false);
    expect(fragment('1')).toBe(true);
    expect(fragment('')).toBe(true);

    const description = describeConfig(
      loadConfig({ MNEMORA_ACTIVITY: 'quiet', MNEMORA_ACTIVITY_FRAGMENT: '0' }, '/tmp/proj'),
    );
    expect(description).toContain('activity: quiet');
    expect(description).toContain('activity_fragment: disabled');
  });
});

describe('activity line builders and declared budgets (S8)', () => {
  it('pins the declared character budgets', () => {
    expect(ACTIVITY_LINE_CHAR_LIMIT).toBe(120);
    expect(ACTIVITY_FRAGMENT_CHAR_LIMIT).toBe(60);
  });

  it('renders the documented example shapes exactly', () => {
    expect(formatIndexLine({ memories: 7, tokens: 320 })).toBe(
      'índice inyectado · 7 memorias · ~320 tokens (estimado)',
    );
    expect(
      formatToolResultLine(
        'mnemora_memory',
        {
          content: [{ type: 'text', text: 'x'.repeat(2400) }],
          details: { action: 'search', count: 4 },
        },
        { action: 'search' },
      ),
    ).toBe('búsqueda · 4 resultados · ~600 tokens (estimado)');
    expect(
      formatToolResultLine(
        'mnemora_advisor',
        {
          content: [{ type: 'text', text: 'verdict: ver-1' }],
          details: {
            action: 'evaluate',
            verdict_id: 'ver-1',
            status: 'PROPOSED',
            intervention_level: 'OBSERVATION',
          },
        },
        { action: 'evaluate', impact: 'MEDIUM' },
      ),
    ).toBe('Advisor · riesgo medio');
    expect(
      formatSaveLine({
        kind: 'convention',
        state: 'CANDIDATE',
        id: 'mem-1',
        fragment: 'Reutilizar el cargador de tokens',
        pending: null,
        level: 'normal',
        fragmentEnabled: true,
      }),
    ).toBe('guardado · convención · «Reutilizar el cargador de tokens» · candidata');
  });

  it('keeps every activity line within its declared character budget and the fragment within 60', () => {
    const longQuery = 'q'.repeat(500);
    const longSymbol = 's'.repeat(512);
    const longContent = 'c'.repeat(2000);
    const longResult = 'r'.repeat(16 * 1024);
    const lines = [
      formatIndexLine({
        memories: 9_999_999,
        tokens: 10_000_000,
        candidates: 9_999_999,
        level: 'verbose',
      }),
      formatSaveLine({
        kind: 'preference',
        state: 'UNCERTAIN',
        id: 'i'.repeat(128),
        fragment: activityFragment(longContent),
        pending: 9_999_999,
        level: 'verbose',
        fragmentEnabled: true,
      }),
      formatToolCallLine('mnemora_memory', { action: 'search', query: longQuery }, 'verbose'),
      formatToolCallLine('mnemora_code', { action: 'impact', symbol: longSymbol }, 'verbose'),
      formatToolResultLine(
        'mnemora_memory',
        {
          content: [{ type: 'text', text: longResult }],
          details: { action: 'search', count: 9_999_999 },
        },
        { action: 'search' },
        'verbose',
      ),
      formatToolResultLine(
        'mnemora_code',
        {
          content: [{ type: 'text', text: longResult }],
          details: {
            action: 'impact',
            root_id: 'r'.repeat(128),
            direct: 9_999_999,
            transitive: 9_999_999,
            truncated: true,
          },
        },
        { action: 'impact', symbol: longSymbol },
        'verbose',
      ),
      formatToolResultLine(
        'mnemora_advisor',
        {
          content: [{ type: 'text', text: longResult }],
          details: { action: 'verdicts', count: 9_999_999 },
        },
        { action: 'verdicts' },
        'verbose',
      ),
      formatToolResultLine(
        'mnemora_context',
        {
          content: [{ type: 'text', text: longResult }],
          details: { action: 'build', sections: 9_999_999, citations: 9_999_999 },
        },
        { action: 'build' },
        'verbose',
      ),
    ];
    for (const line of lines) {
      expect(line, 'activity line').not.toBeNull();
      const text = line ?? '';
      expect(text.length, text).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
      expect(text).not.toContain('\n');
    }
    expect(activityFragment(longContent).length).toBeLessThanOrEqual(ACTIVITY_FRAGMENT_CHAR_LIMIT);
    const fragment = activityFragment(longContent);
    expect(fragment.endsWith('…')).toBe(true);
  });

  it('filters sensitive data before clipping the fragment to 60 characters', () => {
    const secret = 'sk-abcdefghijklmnopqrstuvwx';
    expect(activityFragment(`prefix ${secret} suffix`)).toBe('prefix [REDACTED] suffix');
    const boundary = `${'A'.repeat(55)} ${secret}`;
    const fragment = activityFragment(boundary);
    expect(fragment.length).toBeLessThanOrEqual(ACTIVITY_FRAGMENT_CHAR_LIMIT);
    expect(fragment).not.toContain('sk-');
    expect(fragment).not.toContain(secret.slice(0, 8));
  });

  it('replaces the configured token and never returns a multi-line fragment', () => {
    const token = 'token-value-0123456789abcdef';
    const activity = createActivity({
      config: loadConfig({ MNEMORA_API_TOKEN: token }, '/tmp/proj'),
      canRenderMessage: false,
    });
    const line = activity.saveNotification({
      kind: 'fact',
      state: 'CANDIDATE',
      id: 'mem-1',
      content: `uses ${token}\nand more`,
    });
    expect(line).not.toBeNull();
    expect(line).toContain('[REDACTED]');
    expect(line).not.toContain(token);
    expect(line).not.toContain('\n');
  });
});

describe('activity layer through the Pi host', () => {
  it('renders a compact one-line tool call and result and keeps the tool result unchanged', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memorySearch = async () => ({
          ok: true,
          value: {
            results: [
              {
                memory_id: 'mem-1',
                tenant_id: 'default',
                project_id: 'proj',
                memory_type: 'PROJECT_MEMORY',
                state: 'ACTIVE',
                confidence: 'HIGH',
                content: 'note',
                score: 0.5,
                scope: 'project',
              },
            ],
          },
        });
      },
    });
    const tool = toolFor(host, 'mnemora_memory');
    expect(typeof tool.renderCall).toBe('function');
    expect(typeof tool.renderResult).toBe('function');

    const args = { action: 'search', query: 'note' };
    const callLines = tool.renderCall!(args, theme, renderContext(args)).render(80);
    expect(callLines).toHaveLength(1);
    expect(callLines[0]).toBe('búsqueda · «note»');

    const result = await runTool(host, 'mnemora_memory', args, ctx);
    const text = resultText(result);
    const resultLines = tool.renderResult!(
      result,
      { expanded: false, isPartial: false },
      theme,
      renderContext(args),
    ).render(80);
    expect(resultLines).toHaveLength(1);
    expect(resultLines[0]).toBe(
      `búsqueda · 1 resultado · ~${Math.ceil(text.length / 4)} tokens (estimado)`,
    );
    expect(resultLines[0]?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
    expect(text).not.toContain('búsqueda · 1 resultado ·');
  });

  it('renders the injected session index message as one bounded activity line without changing its content', async () => {
    const { host, ctx, time } = setupExtension();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );
    const message = resultMessage(results);
    expect(message?.customType).toBe(SESSION_INDEX_CUSTOM_TYPE);
    expect(message?.display).toBe(true);
    const content = String(message?.content ?? '');
    const details = message?.details as Record<string, unknown> | undefined;
    expect(details?.memories).toBe(7);
    expect(details?.candidates).toBe(1);
    expect(details?.tokens).toBe(Math.ceil(content.length / 4));

    const renderer = host.messageRenderers.get(SESSION_INDEX_CUSTOM_TYPE);
    expect(renderer).toBeDefined();
    const component = renderer!(
      { customType: SESSION_INDEX_CUSTOM_TYPE, content, details },
      { expanded: false },
      theme,
    );
    const lines = component?.render(80) ?? [];
    expect(lines).toHaveLength(1);
    expect(lines[0]).toBe(
      `índice inyectado · 7 memorias · ~${Math.ceil(content.length / 4)} tokens (estimado)`,
    );
    expect(lines[0]?.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
    expect(content).not.toContain('índice inyectado');
    expect(ctx.ui.notifications).toEqual([]);
    await time.flush();
  });

  it('keeps the injected index hidden when the host cannot render custom messages', async () => {
    const time = new FakeTime();
    const { fetchImpl } = createFetch((request) => {
      if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
      if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
      if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
      if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (request.url.pathname === '/v1/memory/session-index') return jsonResponse(sampleIndex);
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const base = new FakeHost();
    const host = {
      on: base.on.bind(base),
      registerTool: base.registerTool.bind(base),
      registerCommand: base.registerCommand.bind(base),
    };
    installExtension(host, {
      env: { MNEMORA_PROJECT_ID: 'proj', MNEMORA_AUTOSTART: '0' },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-no-renderer' });
    await base.emit('session_start', { reason: 'startup' }, ctx);
    const results = await base.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );
    expect(resultMessage(results)?.display).toBe(false);
  });

  it('sends the save notification with kind, filtered fragment, state and pending count', async () => {
    const pending = new FakePending();
    pending.setSummary({ count: 2, display: '2' });
    pending.review = { count: 1, display: '1' };
    const { host, ctx } = setupTools({
      pending,
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: false,
            suggested_kind: 'convention',
          },
        });
      },
    });
    await runTool(
      host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      ctx,
    );
    expect(ctx.ui.notifications).toEqual([
      {
        message:
          'guardado · convención · «Reutilizar el cargador de tokens» · candidata · pendientes 3',
        level: 'info',
      },
    ]);
  });

  it('shows only the id and kind when the fragment is turned off', async () => {
    const { host, ctx } = setupTools({
      env: { MNEMORA_ACTIVITY_FRAGMENT: '0' },
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: false,
            suggested_kind: 'convention',
          },
        });
      },
    });
    await runTool(
      host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      ctx,
    );
    expect(ctx.ui.notifications).toEqual([
      { message: 'guardado · convención · mem-1', level: 'info' },
    ]);
  });

  it('uses the verbosity levels: quiet shows errors and decisions only, verbose adds detail', async () => {
    const quiet = setupTools({
      env: { MNEMORA_ACTIVITY: 'quiet' },
      configure: (fake) => {
        fake.handlers.memorySearch = async () => ({
          ok: true,
          value: {
            results: [
              {
                memory_id: 'mem-1',
                tenant_id: 'default',
                project_id: 'proj',
                memory_type: 'PROJECT_MEMORY',
                state: 'ACTIVE',
                confidence: 'HIGH',
                content: 'note',
                score: 0.5,
                scope: 'project',
              },
            ],
          },
        });
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: false,
            suggested_kind: 'convention',
          },
        });
        fake.handlers.advisorEvaluate = async () => ({
          ok: true,
          value: {
            verdict_id: 'ver-1',
            status: 'PROPOSED',
            intervention_level: 'OBSERVATION',
            context_hash: 'h',
            dictamen: {
              confidence: 'HIGH',
              recommendation: 'prefer A',
              alternatives_considered: [],
              evidence_and_sources: [],
            },
          },
        });
      },
    });
    const quietTool = toolFor(quiet.host, 'mnemora_memory');
    const searchArgs = { action: 'search', query: 'note' };
    expect(quietTool.renderCall!(searchArgs, theme, renderContext(searchArgs)).render(80)).toEqual(
      [],
    );
    await runTool(quiet.host, 'mnemora_memory', searchArgs, quiet.ctx);
    const searchResult = await runTool(quiet.host, 'mnemora_memory', searchArgs, quiet.ctx);
    expect(
      quietTool.renderResult!(
        searchResult,
        { expanded: false, isPartial: false },
        theme,
        renderContext(searchArgs),
      ).render(80),
    ).toEqual([]);

    const errorResult = await runTool(
      quiet.host,
      'mnemora_memory',
      { action: 'decide' },
      quiet.ctx,
    );
    const errorLines = quietTool.renderResult!(
      errorResult,
      { expanded: false, isPartial: false },
      theme,
      renderContext({ action: 'decide' }),
    ).render(80);
    expect(errorLines).toEqual(['memoria · error · invalid']);

    const advisor = toolFor(quiet.host, 'mnemora_advisor');
    const advisorArgs = { action: 'evaluate', question: 'Which option?', impact: 'MEDIUM' };
    const verdict = await runTool(quiet.host, 'mnemora_advisor', advisorArgs, quiet.ctx);
    expect(
      advisor.renderResult!(
        verdict,
        { expanded: false, isPartial: false },
        theme,
        renderContext(advisorArgs),
      ).render(80),
    ).toEqual(['Advisor · riesgo medio']);

    // Quiet shows errors and decisions only: the verdict notification stays and the
    // save line is suppressed.
    expect(quiet.ctx.ui.notifications).toEqual([
      { message: 'advisor verdict created: ver-1 (MEDIUM, OBSERVATION)', level: 'info' },
    ]);
    await runTool(
      quiet.host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      quiet.ctx,
    );
    expect(quiet.ctx.ui.notifications).toHaveLength(1);

    const verbose = setupTools({
      env: { MNEMORA_ACTIVITY: 'verbose' },
      configure: (fake) => {
        fake.handlers.memorySearch = async () => ({
          ok: true,
          value: {
            results: [
              {
                memory_id: 'mem-1',
                tenant_id: 'default',
                project_id: 'proj',
                memory_type: 'PROJECT_MEMORY',
                state: 'ACTIVE',
                confidence: 'HIGH',
                content: 'note',
                score: 0.5,
                scope: 'project',
              },
            ],
          },
        });
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: false,
            suggested_kind: 'convention',
          },
        });
      },
    });
    const verboseTool = toolFor(verbose.host, 'mnemora_memory');
    const verboseArgs = { action: 'search', query: 'note' };
    const verboseResult = await runTool(verbose.host, 'mnemora_memory', verboseArgs, verbose.ctx);
    const text = resultText(verboseResult);
    expect(
      verboseTool.renderResult!(
        verboseResult,
        { expanded: false, isPartial: false },
        theme,
        renderContext(verboseArgs),
      ).render(80),
    ).toEqual([
      `búsqueda · 1 resultado · ${text.length} caracteres · ~${Math.ceil(text.length / 4)} tokens (estimado)`,
    ]);
    await runTool(
      verbose.host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      verbose.ctx,
    );
    expect(verbose.ctx.ui.notifications).toEqual([
      {
        message: 'guardado · convención · «Reutilizar el cargador de tokens» · candidata · mem-1',
        level: 'info',
      },
    ]);
  });

  it('turns the activity layer off with MNEMORA_ACTIVITY=off and stays fail-open', async () => {
    const off = setupTools({
      env: { MNEMORA_ACTIVITY: 'off' },
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: false,
            suggested_kind: 'convention',
          },
        });
      },
    });
    const tool = toolFor(off.host, 'mnemora_memory');
    const args = { action: 'search', query: 'note' };
    expect(tool.renderCall!(args, theme, renderContext(args)).render(80)).toEqual([]);
    const result = await runTool(off.host, 'mnemora_memory', args, off.ctx);
    expect(
      tool.renderResult!(
        result,
        { expanded: false, isPartial: false },
        theme,
        renderContext(args),
      ).render(80),
    ).toEqual([]);
    await runTool(
      off.host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      off.ctx,
    );
    expect(off.ctx.ui.notifications).toEqual([]);

    const activity = createActivity({
      config: loadConfig({}, '/tmp/proj'),
      canRenderMessage: true,
    });
    const throwing = {
      content: [{ type: 'text' as const, text: 'x' }],
      details: {
        get action(): string {
          throw new Error('boom');
        },
      },
    };
    const options = { expanded: false, isPartial: false };
    const context = renderContext(null);
    expect(() =>
      activity.renderToolResult('mnemora_memory', throwing, options, context),
    ).not.toThrow();
    expect(
      activity.renderToolResult('mnemora_memory', throwing, options, context).render(80),
    ).toEqual([]);
  });

  it('keeps the index line hidden in quiet mode and shows the candidate count in verbose mode', async () => {
    const quiet = setupExtension({ env: { MNEMORA_ACTIVITY: 'quiet' } });
    await quiet.host.emit('session_start', { reason: 'startup' }, quiet.ctx);
    const quietMessage = resultMessage(
      await quiet.host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: 'hola' },
        quiet.ctx,
      ),
    );
    expect(quietMessage?.display).toBe(false);

    const verbose = setupExtension({ env: { MNEMORA_ACTIVITY: 'verbose' } });
    await verbose.host.emit('session_start', { reason: 'startup' }, verbose.ctx);
    const verboseMessage = resultMessage(
      await verbose.host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: 'hola' },
        verbose.ctx,
      ),
    );
    expect(verboseMessage?.display).toBe(true);
    const content = String(verboseMessage?.content ?? '');
    const renderer = verbose.host.messageRenderers.get(SESSION_INDEX_CUSTOM_TYPE);
    const lines =
      renderer?.(
        {
          customType: SESSION_INDEX_CUSTOM_TYPE,
          content,
          details: verboseMessage?.details as Record<string, unknown>,
        },
        { expanded: false },
        theme,
      )?.render(80) ?? [];
    expect(lines).toEqual([
      `índice inyectado · 7 memorias · ~${Math.ceil(content.length / 4)} tokens (estimado) · 1 por revisar`,
    ]);
  });
});

describe('activity preserves existing behavior', () => {
  it('does not change tool results, details or the duplicate notification rule', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({
          ok: true,
          value: {
            memory_id: 'mem-1',
            state: 'CANDIDATE',
            duplicate: true,
            suggested_kind: 'convention',
          },
        });
      },
    });
    const result = await runTool(
      host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'Reutilizar el cargador de tokens',
        evidence_ref: 'src/app.py',
      },
      ctx,
    );
    expect(result.details).toEqual({
      action: 'submit_observation',
      memory_id: 'mem-1',
      state: 'CANDIDATE',
      duplicate: true,
    });
    expect(ctx.ui.notifications).toEqual([]);
    expect(sampleTimestamp).toBe('2026-02-03T12:00:05+00:00');
    expect(
      formatToolCallLine('mnemora_advisor', { action: 'evaluate', impact: 'MEDIUM' }, 'normal'),
    ).toBe('Advisor · riesgo medio');
  });
});
