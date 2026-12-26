import { describe, expect, it } from 'vitest';
import { describeConfig, loadConfig } from '../src/config';
import {
  FIRST_TURN_CHAR_LIMIT,
  FIRST_TURN_ESTIMATED_TOKEN_BUDGET,
  FIRST_TURN_MAX_ATTEMPTS,
  renderFirstTurnSignal,
} from '../src/first-turn';
import { estimateSpendTokens } from '../src/spend';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth, type RecordedRequest } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { sampleCaptureResponse, sampleReady } from './samples';

const sampleSignal = {
  tenant_id: 'default',
  project_id: 'proj',
  pending_proposals: 2,
  changed_anchored_memories: 1,
};

const changedSignal = {
  ...sampleSignal,
  pending_proposals: 3,
  changed_anchored_memories: 2,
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

interface SetupOptions {
  readonly firstTurn: (request: RecordedRequest) => Response | Promise<Response>;
  readonly env?: Record<string, string | undefined>;
}

function setup(options: SetupOptions) {
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    if (request.url.pathname === '/v1/spend') return jsonResponse({ accepted: 1, duplicates: 0 });
    if (request.url.pathname === '/v1/memory/first-turn') return options.firstTurn(request);
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const host = new FakeHost();
  installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_FLUSH_INTERVAL_MS: '250',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      ...(options.env ?? {}),
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-first-turn' });
  const signalRequests = () =>
    requests.filter((request) => request.url.pathname === '/v1/memory/first-turn');
  const spendEntries = () =>
    requests
      .filter((request) => request.url.pathname === '/v1/spend')
      .flatMap(
        (request) =>
          (
            JSON.parse(request.body ?? '{}') as {
              entries?: {
                source?: string;
                feature?: string;
                reason_code?: string;
                characters?: number;
                session_id?: string;
              }[];
            }
          ).entries ?? [],
      );
  return { time, requests, host, ctx, signalRequests, spendEntries };
}

function signalMessages(results: unknown[]): Record<string, unknown>[] {
  const messages: Record<string, unknown>[] = [];
  for (const result of results) {
    if (typeof result !== 'object' || result === null) continue;
    const message = (result as Record<string, unknown>).message;
    if (typeof message === 'object' && message !== null) {
      const record = message as Record<string, unknown>;
      if (String(record.customType ?? '').includes('first-turn')) messages.push(record);
    }
  }
  return messages;
}

async function startSession(host: FakeHost, ctx: FakeContext, time?: FakeTime): Promise<void> {
  await host.emit('session_start', { reason: 'startup' }, ctx);
  if (time !== undefined) await time.flush();
}

const ENABLED = { MNEMORA_FIRST_TURN: '1' };

describe('first-turn signal switch (S7)', () => {
  it('is off by default: no request and no injected message', async () => {
    const config = loadConfig({}, '/tmp/proj');
    expect(config.firstTurn).toEqual({ enabled: false });
    expect(Object.isFrozen(config.firstTurn)).toBe(true);
    expect(describeConfig(config)).toContain('first_turn: disabled');
    expect(describeConfig(loadConfig(ENABLED, '/tmp/proj'))).toContain('first_turn: enabled');

    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
    });
    await startSession(host, ctx, time);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );

    expect(signalMessages(results)).toEqual([]);
    expect(signalRequests()).toHaveLength(0);
    expect(host.handlerErrors).toEqual([]);
  });

  it('injects one bounded line with both counts when enabled and the sum is not zero', async () => {
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );

    const messages = signalMessages(results);
    expect(messages).toHaveLength(1);
    const content = String(messages[0]?.content ?? '');
    expect(content).toBe(
      'Mnemora · primer turno · 2 propuestas pendientes · 1 memoria con código cambiado',
    );
    expect(content.length).toBeLessThanOrEqual(FIRST_TURN_CHAR_LIMIT);
    expect(content).not.toMatch(/[\r\n]/);
    expect(messages[0]?.display).toBe(true);
    const requests = signalRequests();
    expect(requests).toHaveLength(1);
    expect(requests[0]?.method).toBe('GET');
    expect(requests[0]?.url.searchParams.get('project_id')).toBe('proj');
    expect(host.handlerErrors).toEqual([]);
  });

  it('injects nothing when the sum of the two counts is zero', async () => {
    const { host, ctx, time, spendEntries, signalRequests } = setup({
      firstTurn: () =>
        jsonResponse({ ...sampleSignal, pending_proposals: 0, changed_anchored_memories: 0 }),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );
    await time.flush();

    expect(signalMessages(results)).toEqual([]);
    expect(signalRequests()).toHaveLength(1);
    expect(spendEntries()).toEqual([]);
  });

  it('renders only counts, never proposal or memory text', async () => {
    const { host, ctx, time } = setup({
      firstTurn: () =>
        jsonResponse({
          ...sampleSignal,
          // Hostile extra fields must never reach the injected line.
          text: 'secret memory content',
          summary: 'proposal summary',
          items: [{ content: 'No usar MongoDB' }],
        }),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );

    const content = String(signalMessages(results)[0]?.content ?? '');
    expect(content).not.toContain('secret memory content');
    expect(content).not.toContain('proposal summary');
    expect(content).not.toContain('No usar MongoDB');
  });

  it('keeps the injected line hidden in quiet and off activity modes while still reporting it', async () => {
    const cases = [
      { level: 'normal', display: true },
      { level: 'verbose', display: true },
      { level: 'quiet', display: false },
      { level: 'off', display: false },
    ] as const;
    for (const testCase of cases) {
      const { host, ctx, time, spendEntries } = setup({
        firstTurn: () => jsonResponse(sampleSignal),
        env: { ...ENABLED, MNEMORA_ACTIVITY: testCase.level },
      });
      await startSession(host, ctx, time);
      const messages = signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'hola' }, ctx),
      );
      await time.flush();

      expect(messages, testCase.level).toHaveLength(1);
      expect(messages[0]?.display, testCase.level).toBe(testCase.display);
      expect(String(messages[0]?.content ?? '')).toBe(
        'Mnemora · primer turno · 2 propuestas pendientes · 1 memoria con código cambiado',
      );
      expect(spendEntries(), testCase.level).toHaveLength(1);
    }
  });

  it('does not call the endpoint while the adapter is off', async () => {
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
      env: { ...ENABLED, MNEMORA_ADAPTER_MODE: 'off' },
    });
    await startSession(host, ctx, time);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );

    expect(signalMessages(results)).toEqual([]);
    expect(signalRequests()).toHaveLength(0);
  });
});

describe('first-turn signal injection rules (S5, S7)', () => {
  it('injects once per session and never twice for unchanged content', async () => {
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
      env: ENABLED,
    });
    await startSession(host, ctx, time);

    const first = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'one' },
      ctx,
    );
    const second = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'two' },
      ctx,
    );

    expect(signalMessages(first)).toHaveLength(1);
    expect(signalMessages(second)).toEqual([]);
    expect(signalRequests()).toHaveLength(1);
  });

  it('re-injects after a compaction only when the line changed', async () => {
    let calls = 0;
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => {
        calls += 1;
        return jsonResponse(calls === 1 ? sampleSignal : changedSignal);
      },
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    expect(
      signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx),
      ),
    ).toHaveLength(1);

    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    const afterCompact = signalMessages(
      await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'two' }, ctx),
    );
    const again = signalMessages(
      await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'three' }, ctx),
    );

    expect(afterCompact).toHaveLength(1);
    expect(String(afterCompact[0]?.content ?? '')).toBe(
      'Mnemora · primer turno · 3 propuestas pendientes · 2 memorias con código cambiado',
    );
    expect(again).toEqual([]);
    expect(signalRequests()).toHaveLength(2);
    expect(host.handlerErrors).toEqual([]);
  });

  it('does not re-inject after a compaction when the line is unchanged', async () => {
    const { host, ctx, time, signalRequests, spendEntries } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    expect(
      signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx),
      ),
    ).toHaveLength(1);

    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    const afterCompact = signalMessages(
      await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'two' }, ctx),
    );
    await time.flush();

    expect(afterCompact).toEqual([]);
    expect(signalRequests()).toHaveLength(2);
    expect(spendEntries()).toHaveLength(1);
    expect(host.handlerErrors).toEqual([]);
  });

  it('starts a new session with its own first injection', async () => {
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => jsonResponse(sampleSignal),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    expect(
      signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx),
      ),
    ).toHaveLength(1);

    ctx.sessionId = 'sess-first-turn-2';
    await host.emit('session_start', { reason: 'new' }, ctx);
    await time.flush();
    const second = signalMessages(
      await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'two' }, ctx),
    );

    expect(second).toHaveLength(1);
    expect(signalRequests()).toHaveLength(2);
  });

  it('fails open on unreachable, slow, error and malformed answers and bounds retries', async () => {
    const cases: {
      readonly name: string;
      readonly handler: (request: RecordedRequest) => Response | Promise<Response>;
    }[] = [
      { name: 'unreachable', handler: () => Promise.reject(new Error('socket down')) },
      { name: 'server error', handler: () => jsonResponse({ detail: 'busy' }, 503) },
      {
        name: 'malformed count',
        handler: () => jsonResponse({ ...sampleSignal, pending_proposals: 'two' }),
      },
      { name: 'malformed json', handler: () => new Response('not json', { status: 200 }) },
    ];

    for (const testCase of cases) {
      const { host, ctx, time, signalRequests } = setup({
        firstTurn: testCase.handler,
        env: ENABLED,
      });
      await startSession(host, ctx, time);
      for (let call = 0; call < FIRST_TURN_MAX_ATTEMPTS + 2; call += 1) {
        const results = await host.emitResults(
          'before_agent_start',
          { messageType: 'user', prompt: `prompt ${call}` },
          ctx,
        );
        expect(signalMessages(results), testCase.name).toEqual([]);
      }
      expect(ctx.ui.notifications, testCase.name).toEqual([]);
      expect(host.handlerErrors, testCase.name).toEqual([]);
      expect(signalRequests(), testCase.name).toHaveLength(FIRST_TURN_MAX_ATTEMPTS);
    }
  });

  it('never blocks before_agent_start past the request timeout budget', async () => {
    const { host, ctx, time, signalRequests } = setup({
      firstTurn: () => new Promise<Response>(() => {}),
      env: { ...ENABLED, MNEMORA_REQUEST_TIMEOUT_MS: '200' },
    });
    await startSession(host, ctx, time);

    let results: unknown[] | null = null;
    const hookPromise = host
      .emitResults('before_agent_start', { messageType: 'user', prompt: 'hola' }, ctx)
      .then((value) => {
        results = value;
      });
    await time.flush();
    await time.advance(200);
    await time.flush();
    const settled = await Promise.race([
      hookPromise.then(() => true),
      new Promise<boolean>((resolve) => {
        setTimeout(() => resolve(false), 50);
      }),
    ]);

    expect(settled).toBe(true);
    expect(signalMessages(results ?? [])).toEqual([]);
    expect(signalRequests()).toHaveLength(1);
    expect(host.handlerErrors).toEqual([]);
  });
});

describe('first-turn signal spending ledger reporting (S2, S7)', () => {
  it('reports each injection with the closed reason code and no content', async () => {
    let calls = 0;
    const { host, ctx, time, spendEntries } = setup({
      firstTurn: () => {
        calls += 1;
        return jsonResponse(calls === 1 ? sampleSignal : changedSignal);
      },
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    const first = String(
      signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx),
      )[0]?.content ?? '',
    );
    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'two' }, ctx);
    await time.flush();

    const entries = spendEntries();
    expect(entries).toHaveLength(2);
    expect(entries[0]).toMatchObject({
      source: 'injection',
      feature: 'first_turn',
      reason_code: 'first_turn_signal',
      session_id: 'sess-first-turn',
      characters: first.length,
    });
    expect(entries[1]?.reason_code).toBe('first_turn_signal');
    expect(entries[1]?.characters).toBeGreaterThan(0);
    for (const entry of entries) {
      expect(JSON.stringify(entry)).not.toContain('Mnemora');
    }
  });
});

describe('first-turn signal declared budget (S8)', () => {
  it('pins the character budget and the estimated-token budget derived from the ratio', () => {
    expect(FIRST_TURN_CHAR_LIMIT).toBe(160);
    expect(FIRST_TURN_ESTIMATED_TOKEN_BUDGET).toBe(40);
    expect(FIRST_TURN_ESTIMATED_TOKEN_BUDGET).toBe(estimateSpendTokens(FIRST_TURN_CHAR_LIMIT));
  });

  it('never exceeds the declared budget for the largest counts', () => {
    const worstCase = renderFirstTurnSignal({
      pending_proposals: Number.MAX_SAFE_INTEGER,
      changed_anchored_memories: Number.MAX_SAFE_INTEGER,
    });

    expect(worstCase).not.toBeNull();
    expect(String(worstCase).length).toBeLessThanOrEqual(FIRST_TURN_CHAR_LIMIT);
    expect(estimateSpendTokens(String(worstCase).length)).toBeLessThanOrEqual(
      FIRST_TURN_ESTIMATED_TOKEN_BUDGET,
    );
  });

  it('reports at most the declared estimated tokens for one injection', async () => {
    const { host, ctx, time, spendEntries } = setup({
      firstTurn: () =>
        jsonResponse({
          ...sampleSignal,
          pending_proposals: Number.MAX_SAFE_INTEGER,
          changed_anchored_memories: Number.MAX_SAFE_INTEGER,
        }),
      env: ENABLED,
    });
    await startSession(host, ctx, time);
    const content = String(
      signalMessages(
        await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'hola' }, ctx),
      )[0]?.content ?? '',
    );
    await time.flush();

    expect(content.length).toBeLessThanOrEqual(FIRST_TURN_CHAR_LIMIT);
    const entries = spendEntries();
    expect(entries).toHaveLength(1);
    expect(entries[0]?.characters).toBe(content.length);
    expect(estimateSpendTokens(entries[0]?.characters ?? 0)).toBeLessThanOrEqual(
      FIRST_TURN_ESTIMATED_TOKEN_BUDGET,
    );
  });
});
