import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import mnemoraExtension from '../src/index';
import { loadConfig } from '../src/config';
import type { PiHost } from '../src/host';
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

const ENV_KEYS = [
  'MNEMORA_URL',
  'MNEMORA_API_TOKEN',
  'MNEMORA_PROJECT_ID',
  'MNEMORA_ADAPTER_MODE',
  'MNEMORA_ALLOW_REMOTE',
  'MNEMORA_BATCH_SIZE',
  'MNEMORA_QUEUE_SIZE',
  'MNEMORA_FLUSH_INTERVAL_MS',
  'MNEMORA_REQUEST_TIMEOUT_MS',
  'MNEMORA_SHUTDOWN_DEADLINE_MS',
  'MNEMORA_AUTOSTART',
  'MNEMORA_AUTOSTART_IDLE_SECONDS',
  'MNEMORA_BACKEND_PYTHON',
] as const;

function withEnv<T>(overrides: Record<string, string>, fn: () => T): T {
  const saved = new Map<string, string | undefined>();
  for (const key of ENV_KEYS) saved.set(key, process.env[key]);
  for (const key of ENV_KEYS) delete process.env[key];
  try {
    for (const [key, value] of Object.entries(overrides)) process.env[key] = value;
    return fn();
  } finally {
    for (const key of ENV_KEYS) {
      const value = saved.get(key);
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
}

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

describe('extension factory shape', () => {
  it('registers the documented tools, commands and observer hooks', () => {
    const host = new FakeHost();
    withEnv({ MNEMORA_ADAPTER_MODE: 'off', MNEMORA_PROJECT_ID: 'proj' }, () =>
      mnemoraExtension(host),
    );

    expect(host.tools.map((tool) => tool.name)).toEqual([
      'mnemora_memory',
      'mnemora_code',
      'mnemora_advisor',
      'mnemora_context',
    ]);
    for (const tool of host.tools) {
      expect(tool.label.length).toBeGreaterThan(0);
      expect(tool.description.length).toBeGreaterThan(0);
      expect(tool.parameters.type).toBe('object');
      expect(typeof tool.execute).toBe('function');
    }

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
    for (const command of host.commands) {
      expect(command.definition.description.length).toBeGreaterThan(0);
      expect(typeof command.definition.handler).toBe('function');
    }

    expect(host.eventNames()).toEqual([
      'before_agent_start',
      'session_start',
      'tool_execution_start',
      'tool_execution_end',
      'session_before_compact',
      'session_compact',
      'session_shutdown',
    ]);
    for (const registration of host.registrations) {
      expect(typeof registration.handler).toBe('function');
    }
  });

  it('never throws into Pi when host registration fails', () => {
    const host = new FakeHost();
    const failing: PiHost = {
      on: () => {
        throw new Error('host registration failed');
      },
      registerTool: host.registerTool.bind(host),
      registerCommand: host.registerCommand.bind(host),
    };
    expect(() =>
      withEnv({ MNEMORA_ADAPTER_MODE: 'off', MNEMORA_PROJECT_ID: 'proj' }, () =>
        mnemoraExtension(failing),
      ),
    ).not.toThrow();
  });
});

describe('extension disabled mode', () => {
  it('sets mnemora: off once with one notify and does no network or timer work', async () => {
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch(() => jsonResponse({ detail: 'unexpected' }, 500));
    const host = new FakeHost();
    const handle = installExtension(host, {
      env: { MNEMORA_ADAPTER_MODE: 'off', MNEMORA_PROJECT_ID: 'proj' },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-off' });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emit('session_start', { reason: 'reload' }, ctx);
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'c1', toolName: 'read', args: { path: 'src/a.ts' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false, result: { content: 'secret' } },
      ctx,
    );
    await time.advance(10_000);

    expect(handle.config.mode).toBe('off');
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: off']);
    expect(ctx.ui.notifications).toHaveLength(1);
    expect(ctx.ui.notifications[0]?.message).toContain('mnemora: off');
    expect(requests).toEqual([]);
    expect(host.handlerErrors).toEqual([]);

    const tool = host.tools.find((entry) => entry.name === 'mnemora_memory');
    expect(tool).toBeDefined();
    const result = await tool!.execute(
      't1',
      { action: 'search', query: 'anything' },
      undefined,
      undefined,
      ctx,
    );
    expect(result.isError).toBe(true);
    expect(result.content[0]?.text).toContain('disabled');
    expect(requests).toEqual([]);

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: off', undefined]);
  });

  it('treats invalid configuration as disabled without throwing', async () => {
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch(() => jsonResponse({ detail: 'unexpected' }, 500));
    const host = new FakeHost();
    const env = { MNEMORA_URL: 'http://example.invalid:8000', MNEMORA_PROJECT_ID: 'proj' };
    const config = loadConfig(env, '/tmp/proj');
    expect(config.canSend).toBe(false);
    expect(config.disabledReason).toBe('remote-host-refused');
    installExtension(host, {
      env,
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-bad' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.advance(10_000);
    expect(ctx.ui.statusTexts()).toEqual(['mnemora: off']);
    expect(ctx.ui.notifications).toHaveLength(1);
    expect(ctx.ui.notifications[0]?.message).toContain('mnemora: off');
    expect(requests).toEqual([]);
    expect(host.handlerErrors).toEqual([]);
  });
});

describe('extension observer wiring', () => {
  it('periodically flushes through the injected timer and clears it at shutdown', async () => {
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch((request) => {
      if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
      if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
      if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
      if (request.url.pathname === '/v1/capture/events') {
        return jsonResponse(sampleCaptureResponse);
      }
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    const handle = installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_FLUSH_INTERVAL_MS: '250',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
      },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-live' });
    const captureRequests = () =>
      requests.filter((request) => request.url.pathname === '/v1/capture/events');

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(captureRequests()).toHaveLength(0);
    expect(handle.config.projectId).toBe('proj');
    expect(handle.lifecycle.source()).toMatch(/^pi-adapter\.[0-9a-f]{8}$/);

    await host.emit(
      'tool_execution_start',
      { toolCallId: 'c1', toolName: 'read', args: { path: 'src/a.ts' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'c1', toolName: 'read', isError: false, result: { content: 'private' } },
      ctx,
    );
    await time.advance(250);
    await time.flush();

    const first = captureRequests();
    expect(first.length).toBeGreaterThanOrEqual(1);
    const firstBody = JSON.parse(first[0]?.body ?? '{}') as {
      project_id?: string;
      events?: { event_type?: string; path_refs?: string[]; tool_name?: string }[];
    };
    expect(firstBody.project_id).toBe('proj');
    expect(firstBody.events?.map((event) => event.event_type)).toEqual([
      'SESSION_STARTED',
      'TOOL_EXECUTED',
    ]);
    expect(firstBody.events?.[1]?.path_refs).toEqual(['src/a.ts']);
    expect(first[0]?.body ?? '').not.toContain('private');

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    const countAfterShutdown = captureRequests().length;
    expect(countAfterShutdown).toBeGreaterThan(first.length);
    const lastBody = JSON.parse(captureRequests()[countAfterShutdown - 1]?.body ?? '{}') as {
      events?: { event_type?: string }[];
    };
    expect(lastBody.events?.map((event) => event.event_type)).toContain('SESSION_ENDED');

    await time.advance(5_000);
    await time.flush();
    expect(captureRequests()).toHaveLength(countAfterShutdown);
    expect(host.handlerErrors).toEqual([]);
  });
});
