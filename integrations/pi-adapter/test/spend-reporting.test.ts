import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { MnemoraClient } from '../src/client';
import type { Result } from '../src/client';
import type { HarnessAssistantMessage, HarnessModel, HarnessModelRegistry } from '../src/host';
import { SPEND_REASON_CODES, SpendReporter, estimateSpendTokens } from '../src/spend';
import {
  MAX_SPEND_BATCH_BYTES,
  MAX_SPEND_BATCH_ENTRIES,
  MAX_SPEND_CHARACTERS,
  type SpendReasonCode,
} from '../src/spend';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth, type RecordedRequest } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { sampleCaptureResponse, sampleReady } from './samples';

const sampleIndex = {
  tenant_id: 'default',
  project_id: 'proj',
  text: [
    'Mnemora · proyecto proj · 1 vigentes, 0 por revisar',
    '[c1] constraint  No usar MongoDB',
    'Detalle: mnemora_memory get <id>',
  ].join('\n'),
  current_count: 1,
  candidate_count: 0,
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

interface SpendBody {
  readonly project_id?: string;
  readonly entries?: {
    readonly entry_id?: string;
    readonly session_id?: string;
    readonly source?: string;
    readonly feature?: string;
    readonly reason_code?: string;
    readonly characters?: number;
    readonly actual_tokens?: number | null;
    readonly used?: boolean | null;
    readonly created_at?: string;
  }[];
}

describe('spend estimation and closed registry (S2)', () => {
  it('estimates tokens from characters with the documented ratio and never below one', () => {
    expect(estimateSpendTokens(0)).toBe(0);
    expect(estimateSpendTokens(1)).toBe(1);
    expect(estimateSpendTokens(4)).toBe(1);
    expect(estimateSpendTokens(5)).toBe(2);
    expect(estimateSpendTokens(1500)).toBe(375);
  });

  it('keeps the adapter registry inside the backend closed list', () => {
    expect(SPEND_REASON_CODES).toEqual([
      'session_start_index',
      'post_compaction_reshow',
      'first_turn_signal',
      'tool_search',
      'tool_guide',
      'tool_context',
      'curator_draft',
      'explicit_user_request',
    ]);
  });

  it('declares and enforces the spend batch budgets (S8)', () => {
    expect(MAX_SPEND_BATCH_ENTRIES).toBeLessThanOrEqual(50);
    const worstCase = {
      project_id: 'p'.repeat(128),
      entries: Array.from({ length: MAX_SPEND_BATCH_ENTRIES }, (_, index) => ({
        entry_id: `${index}`.padEnd(128, 'e'),
        session_id: 's'.repeat(128),
        source: 'curator_model',
        feature: 'f'.repeat(64),
        reason_code: 'explicit_user_request',
        characters: MAX_SPEND_CHARACTERS,
        created_at: '2026-02-03T12:00:00.000Z',
        actual_tokens: 10_000_000,
        used: true,
      })),
    };
    const bytes = new TextEncoder().encode(JSON.stringify(worstCase)).length;
    expect(bytes).toBeLessThanOrEqual(MAX_SPEND_BATCH_BYTES);
    // Reporting adds zero injected tokens: it only writes to the ledger.
    expect(JSON.stringify(worstCase)).not.toContain('content');
  });
});

describe('SpendReporter fail-open, batching and breaker (S2)', () => {
  const baseConfig = {
    url: 'http://127.0.0.1:8000',
    token: 'token-value-0123456789abcdef',
    projectId: 'proj',
    projectDisplayName: 'proj',
    mode: 'observer',
    canSend: true,
    disabledReason: null,
    limits: {
      batchSize: 20,
      queueSize: 50,
      flushIntervalMs: 2000,
      requestTimeoutMs: 200,
      shutdownDeadlineMs: 200,
    },
    autostart: { enabled: false, idleSeconds: 300 },
    activity: { level: 'normal', fragment: true },
    autoIndex: { enabled: false, debounceSeconds: 20, minIntervalSeconds: 60 },
    firstTurn: { enabled: false },
  } as const;

  function recordingClient(
    outcome: (batch: unknown) => Result<{ accepted: number; duplicates: number }>,
  ) {
    const batches: unknown[] = [];
    return {
      batches,
      postSpend: async (
        batch: unknown,
      ): Promise<Result<{ accepted: number; duplicates: number }>> => {
        batches.push(batch);
        return outcome(batch);
      },
    };
  }

  it('sends only metadata, refuses unknown reason codes locally and never sends content', async () => {
    const time = new FakeTime();
    const client = recordingClient(() => ({ ok: true, value: { accepted: 1, duplicates: 0 } }));
    let nextId = 0;
    const reporter = new SpendReporter({
      config: baseConfig,
      client,
      clock: time,
      newEntryId: () => `entry-${(nextId += 1)}`,
    });

    expect(
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        // An invented code is refused locally before anything is sent.
        reasonCode: 'invented_code' as SpendReasonCode,
        characters: 100,
        sessionId: 'sess-1',
      }),
    ).toBe(false);
    await time.flush();
    expect(client.batches).toEqual([]);

    expect(
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 400,
        sessionId: 'sess-1',
      }),
    ).toBe(true);
    await time.flush();

    expect(client.batches).toHaveLength(1);
    const batch = client.batches[0] as SpendBody;
    expect(batch.project_id).toBe('proj');
    expect(batch.entries).toEqual([
      {
        entry_id: 'entry-1',
        session_id: 'sess-1',
        source: 'injection',
        feature: 'session_index',
        reason_code: 'session_start_index',
        characters: 400,
        created_at: '1970-01-01T00:00:00.000Z',
      },
    ]);
    expect(Object.keys(batch.entries?.[0] ?? {})).not.toContain('content');
  });

  it('drops invalid session ids and clamps characters before sending', async () => {
    const time = new FakeTime();
    const client = recordingClient(() => ({ ok: true, value: { accepted: 1, duplicates: 0 } }));
    const reporter = new SpendReporter({
      config: baseConfig,
      client,
      clock: time,
      newEntryId: () => 'entry-x',
    });

    expect(
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 10,
        sessionId: 'bad session id',
      }),
    ).toBe(false);
    expect(
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 10,
        sessionId: null,
      }),
    ).toBe(false);
    await time.flush();
    expect(client.batches).toEqual([]);

    expect(
      reporter.report({
        source: 'curator_model',
        feature: 'curator',
        reasonCode: 'curator_draft',
        characters: 20_000_000,
        sessionId: 'sess-1',
        actualTokens: 30,
      }),
    ).toBe(true);
    await time.flush();
    const entry = (client.batches[0] as SpendBody).entries?.[0];
    expect(entry?.characters).toBe(10_000_000);
    expect(entry?.actual_tokens).toBe(30);
  });

  it('batches at most 50 entries and reuses entry ids when retrying after unavailable', async () => {
    const time = new FakeTime();
    let fail = true;
    const client = recordingClient(() =>
      fail
        ? {
            ok: false,
            error: {
              kind: 'unavailable',
              message: 'service unavailable',
              status: 503,
              retryAfterMs: null,
            },
          }
        : { ok: true, value: { accepted: 1, duplicates: 0 } },
    );
    let nextId = 0;
    const reporter = new SpendReporter({
      config: baseConfig,
      client,
      clock: time,
      queueSize: 100,
      newEntryId: () => `entry-${(nextId += 1)}`,
    });

    for (let index = 0; index < 51; index += 1) {
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 4,
        sessionId: 'sess-1',
      });
    }
    await time.flush();
    expect(client.batches).toHaveLength(1);
    expect((client.batches[0] as SpendBody).entries).toHaveLength(50);

    fail = false;
    await reporter.flush(1000);
    const allEntryIds = client.batches.flatMap(
      (batch) => (batch as SpendBody).entries?.map((entry) => entry.entry_id) ?? [],
    );
    const unique = new Set(allEntryIds);
    expect(unique.size).toBe(51);
    expect(reporter.snapshot().sent).toBe(51);
    expect(reporter.snapshot().queued).toBe(0);
  });

  it('flush keeps draining within its own deadline after joining a shorter active drain', async () => {
    const time = new FakeTime();
    const batches: SpendBody[] = [];
    const releases: (() => void)[] = [];
    const ok = { ok: true as const, value: { accepted: 1, duplicates: 0 } };
    const client = {
      postSpend: (batch: unknown): Promise<Result<{ accepted: number; duplicates: number }>> => {
        batches.push(batch as SpendBody);
        if (batches.length === 1) {
          return new Promise((resolve) => {
            releases.push(() => resolve(ok));
          });
        }
        return Promise.resolve(ok);
      },
    };
    let nextId = 0;
    const reporter = new SpendReporter({
      config: baseConfig,
      client,
      clock: time,
      queueSize: 100,
      newEntryId: () => `entry-${(nextId += 1)}`,
    });
    const report = () =>
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 4,
        sessionId: 'sess-1',
      });

    expect(report()).toBe(true);
    // The scheduled drain starts with the request timeout (200 ms) as its bound.
    await time.flush();
    expect(batches).toHaveLength(1);
    // One entry is in flight and 50 more arrive mid-drain: more than one batch.
    for (let index = 0; index < 50; index += 1) expect(report()).toBe(true);
    const flush = reporter.flush(1000);
    // The clock passes the active drain's own 200 ms deadline but stays inside
    // the flush's 1000 ms deadline.
    await time.advance(250);
    releases.shift()?.();
    await time.flush();
    await flush;

    expect(reporter.snapshot().sent).toBe(51);
    expect(reporter.snapshot().queued).toBe(0);
    expect(reporter.snapshot().inflight).toBe(0);
    expect(batches).toHaveLength(2);
    const ids = batches.flatMap((batch) => batch.entries?.map((entry) => entry.entry_id) ?? []);
    expect(new Set(ids).size).toBe(51);
  });

  it('flush stops after a retryable failure and keeps the batch for a later retry', async () => {
    const time = new FakeTime();
    let calls = 0;
    const reporter = new SpendReporter({
      config: baseConfig,
      clock: time,
      newEntryId: () => 'entry-1',
      client: {
        postSpend: async () => {
          calls += 1;
          return {
            ok: false as const,
            error: {
              kind: 'unavailable' as const,
              message: 'service unavailable',
              status: 503,
              retryAfterMs: null,
            },
          };
        },
      },
    });

    reporter.report({
      source: 'injection',
      feature: 'session_index',
      reasonCode: 'session_start_index',
      characters: 4,
      sessionId: 'sess-1',
    });
    await time.flush();
    expect(calls).toBe(1);
    await reporter.flush(1000);
    expect(calls).toBe(2);
    expect(reporter.snapshot().inflight).toBe(1);
    expect(reporter.snapshot().queued).toBe(0);
    // Nothing retries on its own after the flush stopped on the failure.
    await time.flush();
    expect(calls).toBe(2);
  });

  it('resolves its flush within the deadline when the ledger never settles (real timer)', async () => {
    const reporter = new SpendReporter({
      config: {
        ...baseConfig,
        limits: { ...baseConfig.limits, requestTimeoutMs: 5000, shutdownDeadlineMs: 60 },
      },
      newEntryId: () => 'entry-1',
      client: { postSpend: () => new Promise(() => undefined) },
    });

    reporter.report({
      source: 'injection',
      feature: 'session_index',
      reasonCode: 'session_start_index',
      characters: 4,
      sessionId: 'sess-1',
    });
    const startedAt = Date.now();
    await expect(reporter.flush(60)).resolves.toBeUndefined();
    expect(Date.now() - startedAt).toBeLessThan(2000);
    expect(reporter.snapshot().inflight).toBe(1);
  });

  it('never throws when the client rejects and opens the breaker after repeated failures', async () => {
    const time = new FakeTime();
    let calls = 0;
    const reporter = new SpendReporter({
      config: baseConfig,
      clock: time,
      newEntryId: () => 'entry-1',
      client: {
        postSpend: async () => {
          calls += 1;
          throw new Error('socket down');
        },
      },
    });

    for (let index = 0; index < 5; index += 1) {
      expect(
        reporter.report({
          source: 'injection',
          feature: 'session_index',
          reasonCode: 'session_start_index',
          characters: 4,
          sessionId: 'sess-1',
        }),
      ).toBe(true);
      await time.flush();
    }

    expect(calls).toBe(3);
    expect(reporter.snapshot().breakerState).toBe('open');
    expect(reporter.snapshot().failures).toBe(3);
  });

  it('bounds the queue and drops the oldest entry when full', async () => {
    const time = new FakeTime();
    const reporter = new SpendReporter({
      config: baseConfig,
      clock: time,
      queueSize: 2,
      newEntryId: () => 'entry-1',
      client: {
        postSpend: async () => ({
          ok: false as const,
          error: {
            kind: 'unavailable' as const,
            message: 'service unavailable',
            status: 503,
            retryAfterMs: null,
          },
        }),
      },
    });

    for (let index = 0; index < 4; index += 1) {
      reporter.report({
        source: 'injection',
        feature: 'session_index',
        reasonCode: 'session_start_index',
        characters: 4,
        sessionId: 'sess-1',
      });
    }
    await time.flush();
    expect(reporter.snapshot().queued).toBeLessThanOrEqual(2);
    expect(reporter.snapshot().dropped).toBeGreaterThanOrEqual(2);
  });
});

describe('MnemoraClient.postSpend', () => {
  it('posts a batch to /v1/spend and parses the counts', async () => {
    const { fetchImpl, requests } = createFetch((request) => {
      if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
      if (request.url.pathname === '/v1/spend') {
        return jsonResponse({ accepted: 1, duplicates: 0 });
      }
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const client = new MnemoraClient({
      baseUrl: 'http://127.0.0.1:8000',
      token: 'token-value-0123456789abcdef',
      projectId: 'proj',
      fetch: fetchImpl,
    });

    const result = await client.postSpend({
      project_id: 'proj',
      entries: [
        {
          entry_id: 'entry-1',
          session_id: 'sess-1',
          source: 'injection',
          feature: 'session_index',
          reason_code: 'session_start_index',
          characters: 400,
          created_at: '2026-02-03T12:00:00.000Z',
        },
      ],
    });

    expect(result).toEqual({ ok: true, value: { accepted: 1, duplicates: 0 } });
    const spendRequest = requests.find((request) => request.url.pathname === '/v1/spend');
    expect(spendRequest?.method).toBe('POST');
    expect(JSON.parse(spendRequest?.body ?? '{}')).toEqual({
      project_id: 'proj',
      entries: [
        {
          entry_id: 'entry-1',
          session_id: 'sess-1',
          source: 'injection',
          feature: 'session_index',
          reason_code: 'session_start_index',
          characters: 400,
          created_at: '2026-02-03T12:00:00.000Z',
        },
      ],
    });
  });
});

function setupExtension(options: {
  readonly spend?: (request: RecordedRequest) => Response | Promise<Response>;
  readonly sessionIndex?: (request: RecordedRequest) => Response | Promise<Response>;
  readonly env?: Record<string, string | undefined>;
  readonly registry?: HarnessModelRegistry;
}) {
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') return jsonResponse(mnemoraHealth);
    if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
    if (request.url.pathname === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (request.url.pathname === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (request.url.pathname === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    if (request.url.pathname === '/v1/memory/session-index') {
      return options.sessionIndex?.(request) ?? jsonResponse(sampleIndex);
    }
    if (request.url.pathname === '/v1/spend') {
      return options.spend?.(request) ?? jsonResponse({ accepted: 1, duplicates: 0 });
    }
    if (request.url.pathname === '/v1/memory/proposals/model-requests') {
      return jsonResponse(sampleCuratorRequest());
    }
    if (request.url.pathname === '/v1/memory/proposals/model-drafts') {
      return jsonResponse({ tenant_id: 'default', project_id: 'proj', proposals: [] }, 201);
    }
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const host = new FakeHost();
  const handle = installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      MNEMORA_SHUTDOWN_DEADLINE_MS: '200',
      ...(options.env ?? {}),
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({
    cwd: '/tmp/proj',
    sessionId: 'sess-spend',
    ...(options.registry === undefined ? {} : { modelRegistry: options.registry }),
  });
  const spendRequests = () => requests.filter((request) => request.url.pathname === '/v1/spend');
  return { time, host, handle, ctx, requests, spendRequests };
}

const sampleModel: HarnessModel = {
  id: 'claude-x',
  provider: 'anthropic',
  api: 'anthropic-messages',
  reasoning: false,
};

function sampleCuratorRequest() {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    profile_id: 'a'.repeat(64),
    request: {
      task: 'draft_memory_relation_proposals',
      memory: {
        memory_id: 'mem-1',
        content: 'SENTINEL_MEMORY_TEXT_MySQL',
        memory_type: 'PROJECT_MEMORY',
        kind: 'fact',
        topic_key: 'db-engine',
      },
      candidates: [
        {
          memory_id: 'mem-2',
          content: 'SENTINEL_CANDIDATE_TEXT_PostgreSQL',
          memory_type: 'PROJECT_MEMORY',
          kind: 'fact',
          topic_key: 'db-engine',
        },
      ],
      excerpts: ['SENTINEL_EXCERPT_TEXT'],
    },
  };
}

function curatorRegistry(answer: HarnessAssistantMessage) {
  const calls: unknown[] = [];
  const registry: HarnessModelRegistry = {
    getAvailable: () => [sampleModel],
    find: (provider, modelId) =>
      provider === sampleModel.provider && modelId === sampleModel.id ? sampleModel : undefined,
    complete: (_model, _context, options) => {
      calls.push(options);
      return Promise.resolve(answer);
    },
  };
  return { registry, calls };
}

let home: HermeticHome | null = null;
let tempDir = '';

beforeEach(() => {
  home = installHermeticHome();
  tempDir = mkdtempSync(join(tmpdir(), 'mnemora-spend-test-'));
});

afterEach(() => {
  home?.restore();
  home = null;
  if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
});

function configureCuratorModels(dir: string): void {
  const modelsDir = join(dir, 'mnemora');
  mkdirSync(modelsDir, { recursive: true });
  writeFileSync(
    join(modelsDir, 'models.json'),
    JSON.stringify({ curator: { model: 'anthropic/claude-x', thinking: 'off' } }),
    'utf8',
  );
}

describe('adapter spend reporting through the extension (S2, W1b)', () => {
  it('reports the session index injection with metadata only', async () => {
    const { host, ctx, time, spendRequests } = setupExtension({});
    await host.emit('session_start', { reason: 'startup' }, ctx);
    const results = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      ctx,
    );
    const message = resultMessage(results);
    expect(message).toBeDefined();
    await time.flush();

    const posted = spendRequests();
    expect(posted).toHaveLength(1);
    const body = JSON.parse(posted[0]?.body ?? '{}') as SpendBody;
    expect(body.project_id).toBe('proj');
    expect(body.entries).toHaveLength(1);
    const entry = body.entries?.[0];
    expect(entry?.session_id).toBe('sess-spend');
    expect(entry?.source).toBe('injection');
    expect(entry?.feature).toBe('session_index');
    expect(entry?.reason_code).toBe('session_start_index');
    expect(entry?.characters).toBe(String(message?.content ?? '').length);
    expect(entry?.created_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    // The message is delivered into the turn, so the injection is known to be used.
    expect(entry?.used).toBe(true);
    expect(posted[0]?.body ?? '').not.toContain('No usar MongoDB');
    expect(posted[0]?.body ?? '').not.toContain('<mnemora_session_index>');
    expect(host.handlerErrors).toEqual([]);
  });

  it('reports the post-compaction re-show with its own reason code', async () => {
    let calls = 0;
    const changed = {
      ...sampleIndex,
      text: `${sampleIndex.text}\n[g2] gotcha      Cuidado con migraciones`,
    };
    const { host, ctx, time, spendRequests } = setupExtension({
      sessionIndex: () => {
        calls += 1;
        return jsonResponse(calls === 1 ? sampleIndex : changed);
      },
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx);
    await time.flush();
    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    const reshow = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'two' },
      ctx,
    );
    await time.flush();

    expect(resultMessage(reshow)).toBeDefined();
    const reasons = spendRequests().flatMap(
      (request) =>
        (JSON.parse(request.body ?? '{}') as SpendBody).entries?.map(
          (entry) => entry.reason_code,
        ) ?? [],
    );
    expect(reasons).toEqual(['session_start_index', 'post_compaction_reshow']);
    expect(host.handlerErrors).toEqual([]);
  });

  it('reports nothing when a compaction re-show is suppressed for unchanged content', async () => {
    const { host, ctx, time, spendRequests } = setupExtension({});
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'one' }, ctx);
    await time.flush();
    await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
    await host.emit(
      'session_compact',
      { reason: 'manual', fromExtension: false, willRetry: false },
      ctx,
    );
    const suppressed = await host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'two' },
      ctx,
    );
    await time.flush();

    expect(resultMessage(suppressed)).toBeUndefined();
    const reasons = spendRequests().flatMap(
      (request) =>
        (JSON.parse(request.body ?? '{}') as SpendBody).entries?.map(
          (entry) => entry.reason_code,
        ) ?? [],
    );
    expect(reasons).toEqual(['session_start_index']);
    expect(host.handlerErrors).toEqual([]);
  });

  it('reports the curator model call with real usage when the harness reports it and no content text', async () => {
    const dir = join(tempDir, 'config');
    configureCuratorModels(dir);
    const answer: HarnessAssistantMessage = {
      content: [{ type: 'text', text: '{"relations":[]}' }],
      stopReason: 'stop',
      usage: { input: 120, output: 30, cacheRead: 0, cacheWrite: 0, totalTokens: 150 },
    };
    const { registry, calls } = curatorRegistry(answer);
    const { host, ctx, time, spendRequests } = setupExtension({
      env: { XDG_CONFIG_HOME: dir },
      registry,
    });
    const curate = host.commands.find((command) => command.name === 'mnemora:curate');
    expect(curate).toBeDefined();
    await host.emit('session_start', { reason: 'startup' }, ctx);
    ctx.ui.answer = true;

    await curate!.definition.handler('mem-1', ctx);
    await time.flush();

    expect(calls).toHaveLength(1);
    const posted = spendRequests();
    expect(posted).toHaveLength(1);
    const body = JSON.parse(posted[0]?.body ?? '{}') as SpendBody;
    const entry = body.entries?.[0];
    expect(entry?.source).toBe('curator_model');
    expect(entry?.feature).toBe('curator');
    expect(entry?.reason_code).toBe('curator_draft');
    expect(entry?.session_id).toBe('sess-spend');
    expect(entry?.actual_tokens).toBe(150);
    expect(entry?.characters).toBeGreaterThan(0);
    // Whether a drafted proposal is later used is decided after the call, so
    // the curator report leaves `used` unset instead of guessing.
    expect(entry?.used).toBeUndefined();
    expect(posted[0]?.body ?? '').not.toContain('"used"');
    const raw = posted[0]?.body ?? '';
    expect(raw).not.toContain('SENTINEL_MEMORY_TEXT');
    expect(raw).not.toContain('SENTINEL_CANDIDATE_TEXT');
    expect(raw).not.toContain('SENTINEL_EXCERPT_TEXT');
    expect(raw).not.toContain('draft_memory_relation_proposals');
    expect(host.handlerErrors).toEqual([]);
  });

  it('is fail-open when the ledger is unavailable: the session still gets its index and no error surfaces', async () => {
    let spendCalls = 0;
    const { host, ctx, time, spendRequests } = setupExtension({
      spend: () => {
        spendCalls += 1;
        return jsonResponse({ detail: 'service unavailable' }, 503);
      },
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);

    for (let call = 0; call < 4; call += 1) {
      const results = await host.emitResults(
        'before_agent_start',
        { messageType: 'user', prompt: `prompt ${call}` },
        ctx,
      );
      if (call === 0) {
        expect(resultMessage(results)).toBeDefined();
      }
      await time.flush();
    }

    expect(spendCalls).toBeLessThanOrEqual(3);
    expect(spendRequests().length).toBeGreaterThanOrEqual(1);
    expect(ctx.ui.notifications.filter((entry) => /spend/i.test(entry.message))).toEqual([]);
    expect(host.handlerErrors).toEqual([]);
  });

  it('is fail-open when the ledger request throws and does nothing while the adapter is off', async () => {
    const throwing = setupExtension({
      spend: () => {
        throw new Error('socket down');
      },
    });
    await throwing.host.emit('session_start', { reason: 'startup' }, throwing.ctx);
    const results = await throwing.host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      throwing.ctx,
    );
    await throwing.time.flush();
    expect(resultMessage(results)).toBeDefined();
    expect(throwing.host.handlerErrors).toEqual([]);

    const off = setupExtension({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await off.host.emit('session_start', { reason: 'startup' }, off.ctx);
    await off.host.emitResults(
      'before_agent_start',
      { messageType: 'user', prompt: 'hola' },
      off.ctx,
    );
    await off.time.flush();
    expect(off.spendRequests()).toEqual([]);
  });

  it('flushes the failed spend batch on session_shutdown, reusing its ids and emptying the queue', async () => {
    let fail = true;
    const { host, ctx, time, spendRequests, handle } = setupExtension({
      spend: () =>
        fail
          ? jsonResponse({ detail: 'service unavailable' }, 503)
          : jsonResponse({ accepted: 1, duplicates: 0 }),
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await host.emitResults('before_agent_start', { messageType: 'user', prompt: 'hola' }, ctx);
    await time.flush();
    const failedAttempts = spendRequests();
    expect(failedAttempts).toHaveLength(1);
    const failedIds = (
      (JSON.parse(failedAttempts[0]?.body ?? '{}') as SpendBody).entries ?? []
    ).map((entry) => entry.entry_id);
    expect(failedIds.length).toBeGreaterThan(0);
    const beforeShutdown = handle.spend.snapshot();
    expect(beforeShutdown.queued + beforeShutdown.inflight).toBe(failedIds.length);

    fail = false;
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();

    // The shutdown itself sends a new request carrying the same entry ids, so a
    // resend is a duplicate on the backend instead of a double count.
    const afterShutdown = spendRequests();
    expect(afterShutdown).toHaveLength(2);
    const retriedIds = (
      (JSON.parse(afterShutdown[1]?.body ?? '{}') as SpendBody).entries ?? []
    ).map((entry) => entry.entry_id);
    expect(retriedIds).toEqual(failedIds);
    const after = handle.spend.snapshot();
    expect(after.queued).toBe(0);
    expect(after.inflight).toBe(0);
    expect(after.sent).toBe(failedIds.length);
    expect(host.handlerErrors).toEqual([]);
  });

  it('preserves the session index contract: one hidden bounded message per session, none when off', async () => {
    const { host, ctx, time } = setupExtension({});
    await host.emit('session_start', { reason: 'startup' }, ctx);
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
    await time.flush();

    const message = resultMessage(first);
    expect(message?.display).toBe(true);
    expect(String(message?.content ?? '').length).toBeLessThanOrEqual(1500);
    expect(resultMessage(second)).toBeUndefined();
    expect(ctx.ui.notifications).toEqual([]);
    expect(host.handlerErrors).toEqual([]);
  });

  it('preserves the curator command contract: drafts are submitted and the notification is unchanged', async () => {
    const dir = join(tempDir, 'config-preserve');
    configureCuratorModels(dir);
    const answer: HarnessAssistantMessage = {
      content: [{ type: 'text', text: '{"relations":[]}' }],
      stopReason: 'stop',
    };
    const { registry } = curatorRegistry(answer);
    const { host, ctx, time } = setupExtension({
      env: { XDG_CONFIG_HOME: dir },
      registry,
    });
    const curate = host.commands.find((command) => command.name === 'mnemora:curate');
    await host.emit('session_start', { reason: 'startup' }, ctx);
    ctx.ui.answer = true;
    await curate!.definition.handler('mem-1', ctx);
    await time.flush();

    const text = ctx.ui.notifications.map((entry) => entry.message).join('\n');
    expect(text).toContain('curator drafted no proposals');
    expect(host.handlerErrors).toEqual([]);
  });
});
