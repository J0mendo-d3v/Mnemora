import { performance } from 'node:perf_hooks';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { CaptureEvent } from '../src/contracts';
import type { CaptureSink } from '../src/lifecycle';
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

class CountingSink implements CaptureSink {
  count = 0;
  flushCalls = 0;

  enqueue(_event: CaptureEvent): boolean {
    this.count += 1;
    return true;
  }

  flush(_deadlineMs: number): Promise<unknown> {
    this.flushCalls += 1;
    return Promise.resolve({ status: 'ok' });
  }

  snapshot(): { readonly status: 'ok' } {
    return { status: 'ok' };
  }
}

function captureFetch() {
  return createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    return jsonResponse({ detail: 'not found' }, 404);
  });
}

describe('extension module loading', () => {
  it('loads via dynamic import and exports a default factory function', async () => {
    const module = await import('../src/index');
    expect(typeof module.default).toBe('function');
  });

  it('registers tools, commands and hooks with the documented Pi shapes', async () => {
    const module = await import('../src/index');
    const host = new FakeHost();
    const saved = process.env.MNEMORA_ADAPTER_MODE;
    process.env.MNEMORA_ADAPTER_MODE = 'off';
    try {
      module.default(host);
    } finally {
      if (saved === undefined) delete process.env.MNEMORA_ADAPTER_MODE;
      else process.env.MNEMORA_ADAPTER_MODE = saved;
    }

    expect(host.tools).toHaveLength(4);
    expect(host.commands).toHaveLength(14);
    expect(new Set(host.eventNames())).toEqual(
      new Set([
        'before_agent_start',
        'session_start',
        'tool_execution_start',
        'tool_execution_end',
        'session_before_compact',
        'session_compact',
        'session_shutdown',
      ]),
    );
    for (const tool of host.tools) {
      expect(typeof tool.name).toBe('string');
      expect(typeof tool.label).toBe('string');
      expect(typeof tool.description).toBe('string');
      expect(typeof tool.parameters).toBe('object');
      expect(tool.parameters.type).toBe('object');
      expect(typeof tool.execute).toBe('function');
    }
    for (const command of host.commands) {
      expect(command.name.startsWith('mnemora:')).toBe(true);
      expect(typeof command.definition.description).toBe('string');
      expect(typeof command.definition.handler).toBe('function');
    }
  });
});

describe('extension load bounds', () => {
  it('keeps 5,000 tool events within queue bounds and handler p99 under 50 ms', async () => {
    const time = new FakeTime();
    const { fetchImpl } = captureFetch();
    const host = new FakeHost();
    const handle = installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_QUEUE_SIZE: '100',
        MNEMORA_BATCH_SIZE: '20',
        MNEMORA_FLUSH_INTERVAL_MS: '250',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
      },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-load' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    const durations: number[] = [];
    for (let index = 0; index < 5_000; index += 1) {
      await host.emit(
        'tool_execution_start',
        { toolCallId: `c${index}`, toolName: 'read', args: { path: 'src/a.ts' } },
        ctx,
      );
      const started = performance.now();
      await host.emit(
        'tool_execution_end',
        {
          toolCallId: `c${index}`,
          toolName: 'read',
          isError: false,
          result: { content: [{ type: 'text', text: 'x'.repeat(100) }] },
        },
        ctx,
      );
      durations.push(performance.now() - started);
    }

    const snapshot = handle.flusher.snapshot();
    expect(snapshot.queued).toBeLessThanOrEqual(100);
    expect(snapshot.queueDropped).toBeGreaterThanOrEqual(4_900);
    durations.sort((left, right) => left - right);
    const p99 = durations[Math.floor(durations.length * 0.99)] ?? 0;
    expect(p99).toBeLessThan(50);
    expect(host.handlerErrors).toEqual([]);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();

    const sink = new CountingSink();
    const fastHost = new FakeHost();
    const fastHandle = installExtension(fastHost, {
      env: { MNEMORA_PROJECT_ID: 'proj', MNEMORA_AUTOSTART: '0' },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImpl,
      sink,
    });
    const fastCtx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-fast' });
    await fastHost.emit('session_start', { reason: 'startup' }, fastCtx);
    await time.flush();
    const fastDurations: number[] = [];
    for (let index = 0; index < 5_000; index += 1) {
      await fastHost.emit(
        'tool_execution_start',
        { toolCallId: `f${index}`, toolName: 'read', args: { path: 'src/a.ts' } },
        fastCtx,
      );
      const started = performance.now();
      await fastHost.emit(
        'tool_execution_end',
        { toolCallId: `f${index}`, toolName: 'read', isError: false, result: null },
        fastCtx,
      );
      fastDurations.push(performance.now() - started);
    }
    fastDurations.sort((left, right) => left - right);
    const fastP99 = fastDurations[Math.floor(fastDurations.length * 0.99)] ?? 0;
    expect(fastP99).toBeLessThan(50);
    expect(sink.count).toBe(5_001);
    expect(fastHandle.lifecycle.stats().seenToolCalls).toBe(5_000);
    expect(fastHost.handlerErrors).toEqual([]);
    await fastHost.emit('session_shutdown', { reason: 'quit' }, fastCtx);
    await time.flush();
    // CPU-heavy test (~600 ms alone); exceeds vitest's default 5 s only under CPU
    // contention. The explicit assertions above (including p99 < 50 ms) remain the
    // regression guard; this timeout only prevents false failures under contention.
  }, 30_000);
});
